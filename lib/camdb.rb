require 'fzf'
require 'yaml'
require 'pry'

class CamDb
  attr_reader :data

  def initialize(manufacturers = nil)
    if manufacturers
      @manufacturers = manufacturers
    else
      available_manufacturers = Dir.glob('data/*.yml').map { |f| File.basename(f, '.yml') }
      @manufacturers = fzf(available_manufacturers, '-m')
    end

    # TODO: data checks; verify that all cameras match meta/schema.yml; 
    # verify that the values of these keys, like form factor, matches form_factors 
    # (and maybe otehr things like boolean should be checked against the value in schema.yml)

    @data_dir = File.join(__dir__, '../data')
    @data = build_dataset
  end

  private
    def build_dataset
      # TODO: build combined yaml dataset
      data = []
      @manufacturers.each do |manufacturer|
        new_data = YAML.load_file(File.join(@data_dir, "#{manufacturer}.yml"))
        # data.merge(new_data)
        data += new_data
      end
      data
    end
end