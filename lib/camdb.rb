require 'fzf'
require 'yaml'
require 'pry'

class CamDb
  attr_reader :data

  def initialize(manufacturers = nil)
    @data_dir = File.join(__dir__, '../data')
    if manufacturers
      @manufacturers = manufacturers
    else
      available_manufacturers = Dir.glob("#{@data_dir}/*.yml").map { |f| File.basename(f, '.yml') }
      @manufacturers = fzf(available_manufacturers, '-m')
    end

    # TODO: data checks; verify that all cameras match meta/schema.yml; 
    # verify that the values of these keys, like form factor, matches form_factors 
    # (and maybe otehr things like boolean should be checked against the value in schema.yml)

    @data = build_dataset
  end

  private
    def build_dataset
      data = []
      @manufacturers.each do |manufacturer|
        new_data = YAML.load_file(File.join(@data_dir, "#{manufacturer}.yml"))
        data += new_data
      end
      data.map {|i| i.transform_keys(&:to_sym)}
    end
end
